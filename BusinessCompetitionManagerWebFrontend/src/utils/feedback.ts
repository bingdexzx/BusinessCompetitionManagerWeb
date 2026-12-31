import { ElMessage, ElMessageBox, type ElMessageBoxOptions } from 'element-plus'
import { errorMessage } from './errors'

const duration = { success: 2200, info: 3000, warning: 4200, error: 5500 }

function show(type: keyof typeof duration, message: string) {
  return ElMessage({
    type,
    message: message.trim(),
    duration: duration[type],
    grouping: true,
    showClose: type === 'warning' || type === 'error',
  })
}

export const notify = {
  success: (message: string) => show('success', message),
  info: (message: string) => show('info', message),
  warning: (message: string) => show('warning', message),
  error: (error: unknown, fallback?: string) => show('error', errorMessage(error, fallback)),
}

function dialog(kind: 'alert' | 'confirm' | 'prompt', danger = false) {
  return (message: ElMessageBoxOptions['message'], title: string, options: ElMessageBoxOptions = {}) => {
    const action = title.match(/^(?:级联)?(删除|清除|清空|移除|撤销|拒绝|取消比赛|回退)/)?.[1]
    return ElMessageBox[kind](message, title, {
      confirmButtonText: kind === 'alert' ? '知道了' : action || '确认',
      cancelButtonText: '取消',
      closeOnClickModal: false,
      ...(kind === 'confirm' || danger ? { type: 'warning' as const } : {}),
      ...(danger ? { confirmButtonClass: 'confirm-danger' } : {}),
      ...options,
    })
  }
}

export const dialogs = {
  alert: dialog('alert'),
  confirm: dialog('confirm'),
  prompt: dialog('prompt'),
  danger: dialog('confirm', true),
  dangerPrompt: dialog('prompt', true),
}
