import type { Interrupt, Role } from "../types";

const vnd = (n: number) => new Intl.NumberFormat("vi-VN").format(n) + " VND";

interface Props {
  interrupt: Interrupt;
  role: Role;
  decided?: "approved" | "rejected";
  busy: boolean;
  onDecide: (approve: boolean) => void;
}

export default function ApprovalCard({ interrupt, role, decided, busy, onDecide }: Props) {
  const canApprove = role === "analyst" || role === "admin";
  return (
    <div className={`approval ${decided ?? "pending"}`}>
      <div className="approval-head">
        <span className="badge warn">Cần duyệt</span>
        <strong>{interrupt.action}</strong>
      </div>
      <dl>
        <dt>Khách hàng</dt>
        <dd>{interrupt.account_id}</dd>
        <dt>Số tiền đề nghị</dt>
        <dd>{vnd(interrupt.requested_vnd)}</dd>
        <dt>Lý do</dt>
        <dd>{interrupt.reason}</dd>
      </dl>
      {decided ? (
        <p className="muted">{decided === "approved" ? "Đã duyệt." : "Đã từ chối — không ghi gì vào ERP."}</p>
      ) : (
        <div className="approval-actions">
          <button className="primary" disabled={busy} onClick={() => onDecide(true)}>
            Duyệt
          </button>
          <button className="ghost" disabled={busy} onClick={() => onDecide(false)}>
            Từ chối
          </button>
          {!canApprove && <span className="muted small">Chỉ analyst/admin được duyệt (viewer sẽ nhận 403).</span>}
        </div>
      )}
    </div>
  );
}
