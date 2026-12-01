// account-api/src/index.ts
export {
  useAccount,
  useAccountDialogHook,
  useAccountLogoutHook,
  useLoginPageHook,
  login,
  reloginWithPassword,
  createAuthInterceptors,
  invalidateLocalSession,
  useSessionInvalidation,
  validatePhone,
  validatePassword,
  validateLoginForm,
  LoginPage,
  AccountDialog,
} from "./api/account-api.api";
export type {
  AccountProfile,
  ValidationResult,
  LoginStatus,
} from "./api/account-api.api";
