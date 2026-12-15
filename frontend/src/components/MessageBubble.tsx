import type { ChatMessage, Role } from "../types";
import ApprovalCard from "./ApprovalCard";

interface Props {
  message: ChatMessage;
  role: Role;
  busy: boolean;
  onDecide: (approve: boolean) => void;
}

export default function MessageBubble({ message, role, busy, onDecide }: Props) {
  return (
    <div className={`msg ${message.role}`}>
      <div className="bubble">
        <div className="content">{message.content}</div>
        {(message.toolCalls?.length || message.deniedTools?.length) ? (
          <div className="chips">
            {message.toolCalls?.map((t) => (
              <span key={`ok-${t}`} className="chip" title="Công cụ đã gọi">
                {t}
              </span>
            ))}
            {message.deniedTools?.map((t) => (
              <span key={`no-${t}`} className="chip denied" title="Bị từ chối theo vai trò">
                ⛔ {t}
              </span>
            ))}
          </div>
        ) : null}
        {message.interrupt && (
          <ApprovalCard
            interrupt={message.interrupt}
            role={role}
            decided={message.decided}
            busy={busy}
            onDecide={onDecide}
          />
        )}
      </div>
    </div>
  );
}
