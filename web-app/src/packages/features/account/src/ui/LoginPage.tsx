// account/src/ui/LoginPage.tsx
import { useState } from "react";
import { useLoginPageHook } from "../hook/AccountHook";
import { useTranslation } from "@ming/i18n";
import { Button, Icon, TextField } from "@ming/ui-common";

export function LoginPage({ onSuccess }: Readonly<{ onSuccess: () => void }>) {
  const { t } = useTranslation("account");
  const [passwordVisible, setPasswordVisible] = useState(false);
  const {
    phone,
    password,
    name,
    setPhone,
    setPassword,
    setName,
    phoneError,
    passwordError,
    nameError,
    submitError,
    status,
    handleSubmit,
  } = useLoginPageHook(onSuccess);

  const loading = status === "loading";

  return (
    <div className="relative flex h-full w-full items-center justify-center overflow-hidden bg-[radial-gradient(ellipse_at_top,_var(--tw-gradient-stops))] from-blue-50 via-[#f5f7fc] to-slate-100 px-4 font-sans">
      <div aria-hidden="true" className="pointer-events-none absolute -left-28 -top-32 h-80 w-80 rounded-full bg-blue-200/30 blur-3xl" />
      <div aria-hidden="true" className="pointer-events-none absolute -bottom-40 -right-24 h-96 w-96 rounded-full bg-indigo-200/30 blur-3xl" />
      <section
        className="relative w-full max-w-[420px] rounded-[30px] border border-white/90 bg-white/90 p-7 shadow-[0_28px_90px_-36px_rgba(30,64,175,0.32)] backdrop-blur-xl animate-ui-rise-in sm:p-9"
        role="form"
        aria-label={t("login.title")}
      >
        <div className="mb-7 flex flex-col items-center">
          <span className="mb-4 flex h-14 w-14 items-center justify-center rounded-[20px] bg-gradient-to-br from-blue-500 to-indigo-600 text-white shadow-lg shadow-blue-600/25"><Icon name="brand" className="h-7 w-7" /></span>
          <h1 className="m-0 text-center text-[26px] font-bold tracking-tight text-slate-800">
            {t("login.title")}
          </h1>
        </div>
        {/* 手机号 */}
        <TextField
          label={t("login.phoneLabel")}
          type="tel"
          autoFocus
          value={phone}
          onChange={(e) => setPhone(e.target.value)}
          placeholder={t("login.phonePlaceholder")}
          error={phoneError}
          disabled={loading}
        />

        {/* 首次注册姓名 */}
        <TextField
          label={t("login.nameLabel")}
          type="text"
          value={name}
          maxLength={64}
          onChange={(e) => setName(e.target.value)}
          placeholder={t("login.namePlaceholder")}
          error={nameError}
          disabled={loading}
        />

        {/* 密码 */}
        <div className="mb-5 text-xs font-semibold tracking-wide text-slate-600">
          <label htmlFor="login-password">
            {t("login.passwordLabel")}
          </label>
          <div className="relative mt-2">
            <input
              id="login-password"
              type={passwordVisible ? "text" : "password"}
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              placeholder={t("login.passwordPlaceholder")}
              onKeyDown={(e) => {
                if (e.key === "Enter" && !loading) void handleSubmit();
              }}
              className={`ui-text-field pr-16 ${passwordError ? "ui-text-field-error" : ""}`}
              disabled={loading}
            />
            <button
              type="button"
              onClick={() => setPasswordVisible((visible) => !visible)}
              aria-label="切换密码可见性"
              aria-pressed={passwordVisible}
              disabled={loading}
              className="absolute inset-y-0 right-3 flex items-center rounded-lg px-1 text-slate-400 transition hover:text-blue-600 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-blue-300 disabled:cursor-not-allowed"
            >
              <Icon name={passwordVisible ? "eyeOff" : "eye"} className="h-5 w-5" />
            </button>
          </div>
          {passwordError && (
            <span className="mt-1 block text-xs text-red-500">
              {passwordError}
            </span>
          )}
        </div>

        {/* 提交错误 */}
        {submitError && (
          <div className="mb-4 rounded-2xl border border-rose-100 bg-rose-50 px-4 py-3 text-sm text-rose-700 animate-ui-fade-in">
            {submitError}
          </div>
        )}

        {/* 密码规则提示 */}
        <p className="m-0 mb-6 text-xs leading-relaxed text-slate-400">
          {t("login.passwordHint")}
        </p>

        {/* 登录按钮 */}
        <Button
          onClick={() => void handleSubmit()}
          disabled={loading}
          className="w-full py-3.5"
        >
          {loading ? (
            <span className="flex items-center gap-2">
              <span className="inline-block h-4 w-4 animate-spin rounded-full border-2 border-white/30 border-t-white" />
              {t("login.submitting")}
            </span>
          ) : (
            t("login.submit")
          )}
        </Button>
      </section>
    </div>
  );
}
