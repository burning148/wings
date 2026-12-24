import { useState, type FormEvent } from "react";
import { ArrowRight, KeyRound, LogOut } from "lucide-react";
import { changeStaffPassword, type StaffAccountProfile } from "../api/auth";
import { ThemeToggleButton } from "./ThemeToggleButton";

interface ForceChangePasswordPageProps {
  staff: StaffAccountProfile;
  onPasswordChanged: (profile: StaffAccountProfile) => void;
  onLogout: () => void;
}

/** 首次登录或管理员重置密码后的强制改密页面（完成前不可绕过进入主界面）。 */
export function ForceChangePasswordPage({
  staff,
  onPasswordChanged,
  onLogout,
}: ForceChangePasswordPageProps) {
  const [currentPassword, setCurrentPassword] = useState("");
  const [newPassword, setNewPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [errorText, setErrorText] = useState<string | null>(null);

  const handleSubmit = async (event: FormEvent) => {
    event.preventDefault();
    if (!currentPassword || !newPassword || !confirmPassword) {
      setErrorText("请完整填写当前密码、新密码与确认密码");
      return;
    }
    if (newPassword.length < 8) {
      setErrorText("新密码长度至少为 8 位");
      return;
    }
    if (newPassword !== confirmPassword) {
      setErrorText("两次输入的新密码不一致");
      return;
    }
    if (newPassword === currentPassword) {
      setErrorText("新密码不能与当前临时密码相同");
      return;
    }

    setSubmitting(true);
    setErrorText(null);
    try {
      const result = await changeStaffPassword(currentPassword, newPassword);
      if (result.ok && result.profile) {
        onPasswordChanged(result.profile);
        return;
      }
      setErrorText(result.errorDetail ?? "修改密码失败，请确认当前密码是否正确");
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="staff-login-page" data-testid="force-change-password-page">
      <ThemeToggleButton className="ws-icon-btn staff-login-theme-btn" iconSize={16} />
      <div className="staff-login-card">
        <div className="staff-login-brand">
          <span className="staff-login-mark" aria-hidden="true">
            <KeyRound size={16} />
          </span>
          <div>
            <h1 className="staff-login-title">请先修改登录密码</h1>
            <p className="staff-login-sub">
              {staff.display_name}（{staff.email}）
            </p>
          </div>
        </div>

        <div className="alert-banner alert-warn" role="status" data-testid="force-change-password-tip">
          <span>您的账号当前使用初始或临时密码，出于合规安全要求，完成修改后方可进入系统。</span>
        </div>

        <form className="staff-login-form" style={{ marginTop: 14 }} onSubmit={(e) => void handleSubmit(e)}>
          <div className="field">
            <label htmlFor="current-password-input">当前初始/临时密码</label>
            <input
              id="current-password-input"
              data-testid="current-password-input"
              type="password"
              value={currentPassword}
              onChange={(e) => setCurrentPassword(e.target.value)}
              placeholder="请输入当前密码"
              autoComplete="current-password"
              disabled={submitting}
              required
            />
          </div>

          <div className="field">
            <label htmlFor="new-password-input">设置新密码（至少 8 位）</label>
            <input
              id="new-password-input"
              data-testid="new-password-input"
              type="password"
              value={newPassword}
              onChange={(e) => setNewPassword(e.target.value)}
              placeholder="请输入新密码"
              autoComplete="new-password"
              disabled={submitting}
              required
            />
          </div>

          <div className="field">
            <label htmlFor="confirm-password-input">确认新密码</label>
            <input
              id="confirm-password-input"
              data-testid="confirm-password-input"
              type="password"
              value={confirmPassword}
              onChange={(e) => setConfirmPassword(e.target.value)}
              placeholder="请再次输入新密码"
              autoComplete="new-password"
              disabled={submitting}
              required
            />
          </div>

          {errorText ? (
            <div
              className="alert-banner alert-danger"
              role="alert"
              data-testid="force-change-password-error"
            >
              <span>{errorText}</span>
            </div>
          ) : null}

          <button
            type="submit"
            className="btn-primary staff-login-submit"
            data-testid="force-change-password-submit"
            disabled={submitting}
          >
            <span>{submitting ? "正在保存..." : "保存新密码并进入系统"}</span>
            <ArrowRight size={15} aria-hidden="true" />
          </button>

          <button
            type="button"
            className="staff-login-secondary-btn"
            data-testid="force-change-password-logout"
            disabled={submitting}
            onClick={onLogout}
          >
            <LogOut size={14} aria-hidden="true" />
            <span>退出登录</span>
          </button>
        </form>
      </div>
    </div>
  );
}
