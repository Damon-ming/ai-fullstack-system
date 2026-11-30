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
    <div className="flex h-full w-full items-center justify-center bg-gray-50 font-sans">
      <section
        className="w-full max-w-[360px] rounded-2xl border border-gray-100 bg-white p-8 shadow-xl"
        role="form"
        aria-label={t("login.title")}
      >
        <h1 className="m-0 mb-6 text-center text-2xl font-bold text-gray-800">
          {t("login.title")}
        </h1>
        {/* 手机号 */}
        <label className="mb-4 block text-xs font-semibold text-gray-500">
          {t("login.phoneLabel")}
          <input
            type="tel"
            autoFocus
            value={phone}
            onChange={(e) => setPhone(e.target.value)}
            placeholder={t("login.phonePlaceholder")}
            className={`mt-1.5 block w-full rounded-xl border bg-gray-50 px-4 py-3 text-gray-700 outline-0 focus:bg-white ${
              phoneError
                ? "border-red-300 focus:border-red-400"
                : "border-gray-200 focus:border-blue-400"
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
        <label className="mb-4 block text-xs font-semibold text-gray-500">
          {t("login.nameLabel")}
          <input
            type="text"
            value={name}
            maxLength={64}
            onChange={(e) => setName(e.target.value)}
            placeholder={t("login.namePlaceholder")}
            className={`mt-1.5 block w-full rounded-xl border bg-gray-50 px-4 py-3 text-gray-700 outline-0 focus:bg-white ${
              nameError
                ? "border-red-300 focus:border-red-400"
                : "border-gray-200 focus:border-blue-400"
            }`}
            disabled={loading}
          />
          {nameError && (
            <span className="mt-1 block text-xs text-red-500">{nameError}</span>
          )}
        </label>

        {/* 密码 */}
        <div className="mb-4 text-xs font-semibold text-gray-500">
          <label htmlFor="login-password">
            {t("login.passwordLabel")}
          </label>
          <div className="relative mt-1.5">
            <input
              id="login-password"
              type={passwordVisible ? "text" : "password"}
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              placeholder={t("login.passwordPlaceholder")}
              onKeyDown={(e) => {
                if (e.key === "Enter" && !loading) void handleSubmit();
              }}
              className={`block w-full rounded-xl border bg-gray-50 px-4 py-3 pr-16 text-gray-700 outline-0 focus:bg-white ${
                passwordError
                  ? "border-red-300 focus:border-red-400"
                  : "border-gray-200 focus:border-blue-400"
              }`}
              disabled={loading}
            />
            <button
              type="button"
              onClick={() => setPasswordVisible((visible) => !visible)}
              aria-label="切换密码可见性"
              aria-pressed={passwordVisible}
              disabled={loading}
              className="absolute inset-y-0 right-3 flex items-center text-gray-500 hover:text-blue-600 disabled:cursor-not-allowed"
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
          <div className="mb-4 rounded-lg bg-red-50 px-4 py-3 text-sm text-red-600">
            {submitError}
          </div>
        )}

        {/* 密码规则提示 */}
        <p className="m-0 mb-5 text-xs text-gray-400">
          {t("login.passwordHint")}
        </p>

        {/* 登录按钮 */}
        <button
          type="button"
          onClick={() => void handleSubmit()}
          disabled={loading}
          className="flex w-full items-center justify-center rounded-xl bg-blue-600 py-3 font-semibold text-white shadow-lg shadow-blue-600/20 transition hover:bg-blue-700 active:scale-[0.98] disabled:cursor-not-allowed disabled:opacity-60"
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
