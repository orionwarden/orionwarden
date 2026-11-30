// orionwarden-dsh — DSH（DeepSeek Harness）侧安装位
//
// v1 只做「安装位 + 环境公告」：插件加载时解析 orionwarden 工具根目录，
// 提供只读环境对象给同进程插件读取，并记录一条加载日志。
// 不注入工具、不拦截调用——工具/内层 guard 注入属于 v1.1（见 README「已知限制」）。

import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { existsSync } from "node:fs";

export const name = "orionwarden-dsh";

// 无必需依赖：宿主只要求本包可加载。
export const inject = [];

const here = dirname(fileURLToPath(import.meta.url));

function resolveHome(ctx) {
  const configured =
    (ctx?.config?.home && String(ctx.config.home)) ||
    process.env.ORIONWARDEN_HOME ||
    "";
  if (configured && existsSync(configured)) return resolve(configured);
  // 本包位于 <工具根>/dsh/ 时，工具根即上一级
  const sibling = resolve(join(here, ".."));
  return existsSync(join(sibling, "demand.py")) ? sibling : "";
}

export function apply(ctx) {
  const home = resolveHome(ctx);
  const info = {
    name,
    version: "1.0.0",
    home,
    demand: home ? join(home, "demand.py") : "",
    available: Boolean(home),
  };
  // 只读公告：不修改宿主状态；同进程插件可用 ctx.get('orionwarden') 读取。
  if (typeof ctx?.provide === "function") {
    ctx.provide("orionwarden", info);
  }
  if (ctx?.logger?.info) {
    ctx.logger.info(
      "[orionwarden] loaded: home=%s demand=%s",
      info.home || "(unresolved)",
      info.demand || "(none)",
    );
  }
  return info;
}

export default { name, inject, apply };
