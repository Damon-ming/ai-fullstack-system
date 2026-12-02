import { registerNS } from "@ming/i18n";
import enUS from "./locales/en-US.json";
import zhCN from "./locales/zh-CN.json";
import zhHK from "./locales/zh-HK.json";

registerNS("chat-chatroom", enUS, zhCN, zhHK);

export * from './ui'
export type * from './api/types'
export { chatUploadHook } from './hook'
