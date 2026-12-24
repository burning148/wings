import { useState, type FormEvent } from "react";
import { ArrowRight, Sparkles } from "lucide-react";
import { loginStaff, type StaffAccountProfile } from "../api/auth";
import { ThemeToggleButton } from "./ThemeToggleButton";

interface StaffLoginPageProps {
  notice?: string | null;
  onAuthenticated: (profile: StaffAccountProfile) => void;
}

export function StaffLoginPage({ notice = null, onAuthenticated }: StaffLoginPageProps) {
  const [account, setAccount] = useState("");
  const [password, setPassword] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [errorText, setErrorText] = useState<string | null>(null);

  const handleSubmit = async (event: FormEvent) => {
    event.preventDefault();
    if (!account.trim() || !password) {
      setErrorText("请输入账号和密码");
      return;
    }
    setSubmitting(true);
    setErrorText(null);
    try {
      const result = await loginStaff(account.trim(), password);
      if (result.ok && result.profile) {
        onAuthenticated(result.profile);
        return;
      }
      setErrorText(result.errorDetail ?? "登录失败，请检查账号或密码");
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="staff-login-page" data-testid="staff-login-page">
      <ThemeToggleButton className="ws-icon-btn staff-login-theme-btn" iconSize={16} />
      <div className="staff-login-card">
        <div className="staff-login-brand">
          <span className="staff-login-mark" aria-hidden="true">
            <Sparkles size={16} />
          </span>
          <div>
            <h1 className="staff-login-title">Wings 智能工作空间</h1>
            <p className="staff-login-sub">灵活用工合规与 AI 协作平台</p>
          </div>
        </div>

        {notice && !errorText ? (
          <div className="alert-banner alert-warn" role="status" data-testid="staff-login-notice">
            <span>{notice}</span>
          </div>
        ) : null}

        <form className="staff-login-form" onSubmit={(e) => void handleSubmit(e)}>
          <div className="field">
            <label htmlFor="staff-account-input">工作邮箱或手机号</label>
            <input
              id="staff-account-input"
              data-testid="staff-account-input"
              type="text"
              value={account}
              onChange={(e) => setAccount(e.target.value)}
              placeholder="name@company.com"
              autoComplete="username"
              disabled={submitting}
              required
            />
          </div>

          <div className="field">
            <label htmlFor="staff-password-input">登录密码</label>
            <input
              id="staff-password-input"
              data-testid="staff-password-input"
              type="password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              placeholder="请输入密码"
              autoComplete="current-password"
              disabled={submitting}
              required
            />
          </div>

          {errorText ? (
            <div className="alert-banner alert-danger" role="alert" data-testid="staff-login-error">
              <span>{errorText}</span>
            </div>
          ) : null}

          <button
            type="submit"
            className="btn-primary staff-login-submit"
            data-testid="staff-login-submit"
            disabled={submitting}
          >
            <span>{submitting ? "正在登录..." : "登录进入工作空间"}</span>
            <ArrowRight size={15} aria-hidden="true" />
          </button>
        </form>
      </div>
    </div>
  );
}
