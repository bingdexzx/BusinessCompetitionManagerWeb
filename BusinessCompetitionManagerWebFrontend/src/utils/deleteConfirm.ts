import { ElMessageBox } from "element-plus";

export interface DeleteImpactItem {
  label: string;
  count: number;
}

/** impact.refs 条目：{ kind, label, count }（label 已可读） */
export interface DeleteImpactRef extends DeleteImpactItem {
  kind?: string;
}

export interface DeleteImpact {
  name?: string;
  /** 契约 GET .../impact：removable=false 表示有外部引用禁止删除；
   *  removable=true 且 refs 非空为级联子配置（需确认级联），refs 空为普通删除确认。 */
  removable?: boolean;
  refs?: DeleteImpactRef[];
  /** 旧字段（children）兼容保留 */
  children?: DeleteImpactItem[];
}

/** HTML 转义：名字/标签来自数据库（可能含 < > & 引号），不能直接拼进 dangerouslyUseHTMLString。 */
function escapeHtml(value: unknown): string {
  return String(value ?? '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;')
}

/**
 * 删除前二次确认：被外部引用则列出引用并阻断，有级联子数据则要求显式确认，否则普通确认。
 * 确认通过 resolve；取消 / 被阻断 reject（调用方不执行删除）。
 * @param name    数据名称（用于提示文案）
 * @param impact  后端级联影响信息（GET .../impact），失败或为空按普通删除处理
 * @param options 自定义提示文案与确认按钮文字
 */
export async function confirmDeleteWithImpact(
  name: string,
  impact?: DeleteImpact | null,
  options?: { baseMessage?: string; confirmText?: string },
): Promise<void> {
  // refs 优先，兼容旧 children 字段
  const refs = impact?.refs || impact?.children || [];

  // 1) 被外部引用 → 不可删除：列出引用并阻断（reject 使调用方走取消分支）
  if (impact && impact.removable === false) {
    const lines =
      refs
        .filter((c) => (c.count || 0) > 0)
        .map((c) => `• ${escapeHtml(c.label)}：${c.count} 条`)
        .join("<br/>") || "• 未知引用";
    const msg =
      `「<b>${escapeHtml(name)}</b>」正在被以下数据引用，<b>无法删除</b>：<br/><br/>` +
      `${lines}<br/><br/>请先解除引用后重试。`;
    await ElMessageBox.alert(msg, "无法删除", {
      type: "warning",
      dangerouslyUseHTMLString: true,
      confirmButtonText: "知道了",
    });
    return Promise.reject(new Error("该数据被引用，无法删除"));
  }

  // 2) 自身级联子配置 → 级联删除警告
  const total = refs.reduce((sum, c) => sum + (c.count || 0), 0);
  if (total > 0) {
    const lines = refs
      .filter((c) => (c.count || 0) > 0)
      .map((c) => `• ${c.label}：${c.count} 条`)
      .join("<br/>");
    const msg =
      `删除「<b>${escapeHtml(name)}</b>」将<b>级联删除</b>以下关联数据，且不可恢复：<br/><br/>` +
      `${lines}<br/><br/>确定继续删除？`;
    await ElMessageBox.confirm(msg, "级联删除警告", {
      type: "warning",
      dangerouslyUseHTMLString: true,
      confirmButtonText: options?.confirmText || "确认级联删除",
      cancelButtonText: "取消",
    });
    return;
  }

  // 3) 普通删除确认
  const msg = options?.baseMessage || `确定删除「${name}」？删除后不可恢复。`;
  await ElMessageBox.confirm(msg, "删除", {
    type: "warning",
    confirmButtonText: "删除",
    cancelButtonText: "取消",
  });
}
