import { useState } from "react";
import { Loader2, Lock } from "lucide-react";
import { api } from "../../api/client";
import type { AuthStatus } from "../../types/nexus";

interface AuthGateProps {
  status: AuthStatus;
  onAuthenticated: () => void;
}

export function AuthGate({ status, onAuthenticated }: AuthGateProps) {
  const [username, setUsername] = useState(status.username || "admin");
  const [password, setPassword] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const isSetup = !status.password_configured;

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setLoading(true);
    setError(null);
    try {
      if (isSetup) {
        await api.authSetup(username, password);
      } else {
        await api.authLogin(username, password);
      }
      onAuthenticated();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Authentication failed.");
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="min-h-screen flex items-center justify-center bg-[#060913] text-slate-100 p-4">
      <div className="glass-panel w-full max-w-md rounded-2xl p-6 space-y-5">
        <div className="flex items-center gap-3">
          <div className="p-2.5 rounded-xl bg-blue-600/20 text-blue-400">
            <Lock className="w-5 h-5" />
          </div>
          <div>
            <h1 className="text-lg font-bold tracking-tight">
              {isSetup ? "Configure NEXUS AI Admin Access" : "Sign in to NEXUS AI"}
            </h1>
            <p className="text-xs text-slate-400">
              {isSetup
                ? "Public/network deployment detected. Create an admin password (min 8 chars)."
                : "Authentication required before accessing API keys and workspaces."}
            </p>
          </div>
        </div>

        <form onSubmit={handleSubmit} className="space-y-3.5">
          <div>
            <label className="block text-xs font-medium mb-1">Username</label>
            <input
              type="text"
              required
              minLength={3}
              value={username}
              onChange={(e) => setUsername(e.target.value)}
              className="w-full rounded-xl bg-[#060913] border border-slate-700 px-3 py-2 text-sm"
            />
          </div>
          <div>
            <label className="block text-xs font-medium mb-1">Password</label>
            <input
              type="password"
              required
              minLength={8}
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              className="w-full rounded-xl bg-[#060913] border border-slate-700 px-3 py-2 text-sm"
            />
          </div>
          {error && (
            <div className="rounded-xl bg-rose-500/10 border border-rose-500/40 px-3 py-2 text-xs text-rose-300">
              {error}
            </div>
          )}
          <button
            type="submit"
            disabled={loading}
            className="w-full nexus-gradient-btn py-2.5 rounded-xl text-sm font-semibold flex items-center justify-center gap-2"
          >
            {loading && <Loader2 className="w-4 h-4 animate-spin" />}
            {isSetup ? "Create Admin & Continue" : "Sign In"}
          </button>
        </form>
      </div>
    </div>
  );
}
