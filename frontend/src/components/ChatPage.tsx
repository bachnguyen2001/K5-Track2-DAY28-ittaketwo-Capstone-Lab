import { useEffect, useMemo, useRef, useState, type FormEvent, type KeyboardEvent } from "react";
import { api, ApiError } from "../api";
import { loadThreads, saveThreads } from "../storage";
import type { ChatMessage, ChatResponse, Session, Thread } from "../types";
import MessageBubble from "./MessageBubble";

const uid = () => Math.random().toString(36).slice(2, 10) + Date.now().toString(36).slice(-4);

const SUGGESTIONS = [
  "Hạn mức tín dụng của C-1001 là bao nhiêu?",
  "Doanh thu xác nhận của C-1001 và dữ liệu lấy từ phiên bản nào?",
  "Điều kiện để nâng hạn mức là gì?",
  "Tạo yêu cầu nâng hạn mức 200 triệu cho C-1001, lý do mở rộng kinh doanh",
];

function newThread(): Thread {
  return { id: uid(), title: "Hội thoại mới", updatedAt: Date.now(), messages: [] };
}

export default function ChatPage({ session, onLogout }: { session: Session; onLogout: () => void }) {
  const [threads, setThreads] = useState<Thread[]>(() => {
    const saved = loadThreads(session.username);
    return saved.length ? saved : [newThread()];
  });
  const [activeId, setActiveId] = useState(() => threads[0].id);
  const [input, setInput] = useState("");
  const [busy, setBusy] = useState(false);
  const [sidebarOpen, setSidebarOpen] = useState(false);
  const endRef = useRef<HTMLDivElement>(null);

  const active = useMemo(() => threads.find((t) => t.id === activeId) ?? threads[0], [threads, activeId]);

  useEffect(() => {
    saveThreads(session.username, threads);
  }, [session.username, threads]);
  useEffect(() => {
    // Trình duyệt mới có thể trả Promise từ scrollIntoView — không được trả nó khỏi effect.
    endRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [active.messages.length, busy]);

  const update = (id: string, fn: (t: Thread) => Thread) =>
    setThreads((ts) => ts.map((t) => (t.id === id ? { ...fn(t), updatedAt: Date.now() } : t)));

  const push = (id: string, msg: ChatMessage) => update(id, (t) => ({ ...t, messages: [...t.messages, msg] }));

  const fromResponse = (r: ChatResponse): ChatMessage => ({
    id: uid(),
    role: "assistant",
    content: r.answer || "(không có nội dung)",
    toolCalls: r.tool_calls,
    deniedTools: r.denied_tools,
    interrupt: r.status === "approval_required" ? r.interrupt : undefined,
  });

  const handleError = (threadId: string, err: unknown) => {
    if (err instanceof ApiError && err.status === 401) {
      onLogout();
      return;
    }
    const text = err instanceof ApiError ? `Lỗi ${err.status}: ${err.message}` : `Lỗi mạng: ${String(err)}`;
    push(threadId, { id: uid(), role: "error", content: text });
  };

  const send = async (text: string) => {
    const message = text.trim();
    if (!message || busy) return;
    const threadId = active.id;
    setInput("");
    update(threadId, (t) => ({
      ...t,
      title: t.messages.length ? t.title : message.slice(0, 48),
      messages: [...t.messages, { id: uid(), role: "user", content: message }],
    }));
    setBusy(true);
    try {
      push(threadId, fromResponse(await api.chat(session.token, message, threadId)));
    } catch (err) {
      handleError(threadId, err);
    } finally {
      setBusy(false);
    }
  };

  const decide = async (msgId: string, approve: boolean) => {
    const threadId = active.id;
    setBusy(true);
    try {
      const r = await api.resume(session.token, threadId, approve);
      update(threadId, (t) => ({
        ...t,
        messages: t.messages.map((m) => (m.id === msgId ? { ...m, decided: approve ? "approved" : "rejected" } : m)),
      }));
      push(threadId, fromResponse(r));
    } catch (err) {
      handleError(threadId, err);
    } finally {
      setBusy(false);
    }
  };

  const onSubmit = (e: FormEvent) => {
    e.preventDefault();
    send(input);
  };
  const onKey = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      send(input);
    }
  };

  const startNew = () => {
    const t = newThread();
    setThreads((ts) => [t, ...ts]);
    setActiveId(t.id);
    setSidebarOpen(false);
  };

  const sorted = [...threads].sort((a, b) => b.updatedAt - a.updatedAt);

  return (
    <div className="app">
      <aside className={`sidebar ${sidebarOpen ? "open" : ""}`}>
        <button className="primary block" onClick={startNew}>
          + Hội thoại mới
        </button>
        <nav>
          {sorted.map((t) => (
            <button
              key={t.id}
              className={`thread ${t.id === active.id ? "active" : ""}`}
              onClick={() => {
                setActiveId(t.id);
                setSidebarOpen(false);
              }}
            >
              <span className="thread-title">{t.title}</span>
              <span className="thread-id">{t.id}</span>
            </button>
          ))}
        </nav>
      </aside>

      <section className="main">
        <header className="topbar">
          <button className="ghost menu" onClick={() => setSidebarOpen((v) => !v)} aria-label="Danh sách hội thoại">
            ☰
          </button>
          <div className="topbar-title">
            <strong>Trợ lý dữ liệu nội bộ</strong>
            <span className="muted small">thread {active.id}</span>
          </div>
          <span className={`badge role-${session.role}`}>{session.username} · {session.role}</span>
          <button className="ghost" onClick={onLogout}>
            Đăng xuất
          </button>
        </header>

        <div className="messages">
          {active.messages.length === 0 && (
            <div className="empty">
              <p className="muted">Gợi ý câu hỏi:</p>
              <div className="suggestions">
                {SUGGESTIONS.map((s) => (
                  <button key={s} className="suggestion" onClick={() => send(s)} disabled={busy}>
                    {s}
                  </button>
                ))}
              </div>
            </div>
          )}
          {active.messages.map((m) => (
            <MessageBubble key={m.id} message={m} role={session.role} busy={busy} onDecide={(a) => decide(m.id, a)} />
          ))}
          {busy && (
            <div className="msg assistant">
              <div className="bubble typing">Đang xử lý…</div>
            </div>
          )}
          <div ref={endRef} />
        </div>

        <form className="composer" onSubmit={onSubmit}>
          <textarea
            value={input}
            onChange={(e) => setInput(e.target.value)}
            onKeyDown={onKey}
            placeholder="Hỏi về khách hàng, đơn hàng, hạn mức, chính sách…  (Enter để gửi, Shift+Enter xuống dòng)"
            rows={2}
            maxLength={4000}
          />
          <button type="submit" className="primary" disabled={busy || !input.trim()}>
            Gửi
          </button>
        </form>
      </section>
    </div>
  );
}
