import { useState, type FormEvent } from "react";
import { Eye, EyeOff, UserRound, LockKeyhole, Moon, Sun } from "lucide-react";
import { loginStaff, type StaffAccountProfile } from "../api/auth";
import { useColorScheme } from "../hooks/useColorScheme";
import { OwlOrbit } from "./OwlOrbit";

interface StaffLoginPageProps {
  notice?: string | null;
  onAuthenticated: (profile: StaffAccountProfile) => void;
}

export function StaffLoginPage({ notice = null, onAuthenticated }: StaffLoginPageProps) {
  const { resolvedScheme, toggleColorScheme } = useColorScheme();
  const night = resolvedScheme === "dark";
  const toggleLabel = night ? "切换到浅色模式" : "切换到深色模式";
  const [focus, setFocus] = useState<"" | "account" | "password">("");
  const [visible, setVisible] = useState(false);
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
    setFocus("");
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
    <main className="wings-login" data-testid="staff-login-page">
      <OwlOrbit
        night={night}
        pose={focus === "password" ? (visible ? "peek" : "hide") :
          focus === "account" ? "read" : "base"}
      />
      <button
        type="button"
        className="owl-theme"
        data-testid="theme-toggle-btn"
        onClick={toggleColorScheme}
        aria-label={toggleLabel}
        title={toggleLabel}
      >
        {night ? <Sun size={18} /> : <Moon size={18} />}
      </button>
      <section className="owl-panel">
        <div className="owl-brand">
          <svg width="50" height="36" viewBox="0 0 50 36" fill="currentColor" aria-hidden="true">
            <path d="M1 12C15 17 30 7 49 1C43 18 11 33 1 12ZM12 25C23 29 36 19 43 15C38 31 21 39 12 25Z"/>
          </svg>
          Wings
        </div>
        <h1>欢迎回来</h1>
        {notice && !errorText ? (
          <div className="alert-banner alert-warn" role="status" data-testid="staff-login-notice">
            <span>{notice}</span>
          </div>
        ) : null}

        <form className="staff-login-form" onSubmit={(e) => void handleSubmit(e)}>
          <div className="field">
            <label htmlFor="staff-account-input">工作邮箱或手机号</label>
            <UserRound size={21} aria-hidden="true" />
            <input
              id="staff-account-input"
              onFocus={() => setFocus("account")}
              onBlur={() => setFocus("")}
              data-testid="staff-account-input"
              type="text"
              value={account}
              onChange={(e) => setAccount(e.target.value)}
              placeholder="工作邮箱或手机号"
              autoComplete="username"
              disabled={submitting}
              required
            />
          </div>

          <div className="field">
            <label htmlFor="staff-password-input">登录密码</label>
            <LockKeyhole size={21} aria-hidden="true" />
            <input
              id="staff-password-input"
              onFocus={() => setFocus("password")}
              onBlur={() => setFocus("")}
              data-testid="staff-password-input"
              type={visible ? "text" : "password"}
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              placeholder="密码"
              autoComplete="current-password"
              disabled={submitting}
              required
            />
            <button
              type="button"
              className="owl-eye"
              onFocus={() => setFocus("password")}
              onBlur={() => setFocus("")}
              aria-label={visible ? "隐藏密码" : "显示密码"}
              onClick={() => setVisible(!visible)}
            >
              {visible ? <EyeOff size={18} /> : <Eye size={18} />}
            </button>
          </div>

          {errorText ? (
            <div className="alert-banner alert-danger" role="alert" data-testid="staff-login-error">
              <span>{errorText}</span>
            </div>
          ) : null}

          <button
            type="submit"
            className="owl-submit"
            data-testid="staff-login-submit"
            disabled={submitting}
          >
            <span>{submitting ? "正在登录..." : "登录"}</span>
          </button>
        </form>
      </section>
    </main>
  );
}
