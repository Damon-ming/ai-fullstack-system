// account/src/ui/LoginPage.tsx
import { useState } from "react";
import { useLoginPageHook } from "../hook/AccountHook";
import { useTranslation } from "@ming/i18n";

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
          <span className="mb-4 flex h-14 w-14 items-center justify-center rounded-[20px] bg-gradient-to-br from-blue-500 to-indigo-600 text-2xl text-white shadow-lg shadow-blue-600/25">✦</span>
          <h1 className="m-0 text-center text-[26px] font-bold tracking-tight text-slate-800">
            {t("login.title")}
          </h1>
        </div>
        {/* 手机号 */}
        <label className="mb-5 block text-xs font-semibold tracking-wide text-slate-600">
          {t("login.phoneLabel")}
          <input
            type="tel"
            autoFocus
            value={phone}
            onChange={(e) => setPhone(e.target.value)}
            placeholder={t("login.phonePlaceholder")}
            className={`mt-2 block w-full rounded-2xl border bg-slate-50/80 px-4 py-3.5 text-sm text-slate-700 outline-0 transition duration-200 focus:bg-white ${
              phoneError
                ? "border-rose-300 focus:border-rose-400 focus:ring-4 focus:ring-rose-100"
                : "border-slate-200 focus:border-blue-400 focus:ring-4 focus:ring-blue-100"
            }`}
            disabled={loading}
          />
          {phoneError && (
            <span className="mt-1 block text-xs text-red-500">
              {phoneError}
            </span>
          )}
        </label>

        {/* 首次注册姓名 */}
        <label className="mb-5 block text-xs font-semibold tracking-wide text-slate-600">
          {t("login.nameLabel")}
          <input
            type="text"
            value={name}
            maxLength={64}
            onChange={(e) => setName(e.target.value)}
            placeholder={t("login.namePlaceholder")}
            className={`mt-2 block w-full rounded-2xl border bg-slate-50/80 px-4 py-3.5 text-sm text-slate-700 outline-0 transition duration-200 focus:bg-white ${
              nameError
                ? "border-rose-300 focus:border-rose-400 focus:ring-4 focus:ring-rose-100"
                : "border-slate-200 focus:border-blue-400 focus:ring-4 focus:ring-blue-100"
            }`}
            disabled={loading}
          />
          {nameError && (
            <span className="mt-1 block text-xs text-red-500">{nameError}</span>
          )}
        </label>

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
              className={`block w-full rounded-2xl border bg-slate-50/80 px-4 py-3.5 pr-16 text-sm text-slate-700 outline-0 transition duration-200 focus:bg-white ${
                passwordError
                  ? "border-rose-300 focus:border-rose-400 focus:ring-4 focus:ring-rose-100"
                  : "border-slate-200 focus:border-blue-400 focus:ring-4 focus:ring-blue-100"
              }`}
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
              {passwordVisible ? (
                <svg
                  aria-hidden="true"
                  viewBox="0 0 24 24"
                  fill="none"
                  stroke="currentColor"
                  strokeWidth="1.8"
                  className="h-5 w-5"
                >
                  <path d="M3 3l18 18" />
                  <path d="M10.6 10.6a2 2 0 002.8 2.8" />
                  <path d="M9.9 5.2A10.8 10.8 0 0112 5c5 0 8.5 4.2 9.5 7-.4 1.1-1.2 2.3-2.3 3.4" />
                  <path d="M6.2 6.2C4.2 7.5 3 9.5 2.5 12c.9 2.8 4.5 7 9.5 7 1.2 0 2.3-.2 3.3-.7" />
                </svg>
              ) : (
                <svg
                  aria-hidden="true"
                  viewBox="0 0 24 24"
                  fill="none"
                  stroke="currentColor"
                  strokeWidth="1.8"
                  className="h-5 w-5"
                >
                  <path d="M2.5 12s3.5-7 9.5-7 9.5 7 9.5 7-3.5 7-9.5 7-9.5-7-9.5-7z" />
                  <circle cx="12" cy="12" r="3" />
                </svg>
              )}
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
        <button
          type="button"
          onClick={() => void handleSubmit()}
          disabled={loading}
          className="flex w-full items-center justify-center rounded-2xl bg-gradient-to-r from-blue-600 to-indigo-600 py-3.5 font-semibold text-white shadow-lg shadow-blue-600/20 transition duration-200 hover:-translate-y-0.5 hover:shadow-xl active:scale-[0.98] disabled:cursor-not-allowed disabled:opacity-60"
        >
          {loading ? (
            <span className="flex items-center gap-2">
              <span className="inline-block h-4 w-4 animate-spin rounded-full border-2 border-white/30 border-t-white" />
              {t("login.submitting")}
            </span>
          ) : (
            t("login.submit")
          )}
        </button>
      </section>
    </div>
  );
}
