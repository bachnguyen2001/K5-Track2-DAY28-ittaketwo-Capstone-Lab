import { useState } from "react";
import ChatPage from "./components/ChatPage";
import LoginPage from "./components/LoginPage";
import { loadSession, saveSession } from "./storage";
import type { Session } from "./types";

export default function App() {
  const [session, setSession] = useState<Session | null>(() => loadSession());

  const onLogin = (s: Session) => {
    saveSession(s);
    setSession(s);
  };
  const onLogout = () => {
    saveSession(null);
    setSession(null);
  };

  return session ? <ChatPage session={session} onLogout={onLogout} /> : <LoginPage onLogin={onLogin} />;
}
