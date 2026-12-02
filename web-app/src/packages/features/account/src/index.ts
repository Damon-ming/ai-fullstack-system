// account/src/index.ts
import { registerNS } from "@ming/i18n";
import enUS from "./locales/en-US.json";
import zhCN from "./locales/zh-CN.json";
import zhHK from "./locales/zh-HK.json";

registerNS("account", enUS, zhCN, zhHK);

export * from "./api";
export * from "./hook";
export * from "./ui";
// api/ 的 login 是原始 fetcher，hook/ 的 login 是业务编排；包入口显式暴露后者
export { login } from "./hook";
