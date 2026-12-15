import { useState, type FormEvent } from "react";
import { api, ApiError } from "../api";
import type { Session } from "../types";

export default function LoginPage({ onLogin }: { onLogin: (s: Session) => void }) {
  const [username, setUsername] = useState("analyst");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const res = await api.login(username, password);
      onLogin({ username, role: res.role, token: res.access_token });
    } catch (err) {
      setError(err instanceof ApiError && err.status === 401 ? "Sai tên đăng nhập hoặc mật khẩu." : String(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <main className="login">
      <form className="login-card" onSubmit={submit}>
        <h1>Trợ lý dữ liệu nội bộ</h1>
        <p className="muted">Hỏi về khách hàng, đơn hàng, hạn mức và chính sách — dữ liệu từ Gold đã công bố.</p>

        <label>
          Tài khoản
          <select value={username} onChange={(e) => setUsername(e.target.value)}>
            <option value="analyst">analyst</option>
            <option value="viewer">viewer</option>
            <option value="admin">admin</option>
          </select>
        </label>
        <label>
          Mật khẩu
          <input
            type="password"
            autoComplete="current-password"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            required
          />
        </label>
        {error && <div className="alert">{error}</div>}
        <button type="submit" className="primary" disabled={busy}>
          {busy ? "Đang đăng nhập…" : "Đăng nhập"}
        </button>
        <p className="hint">Mật khẩu lấy từ <code>ANALYST_PASSWORD</code> / <code>VIEWER_PASSWORD</code> trong <code>.env</code>.</p>
      </form>
    </main>
  );
}
