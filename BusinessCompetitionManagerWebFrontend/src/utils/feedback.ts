import { ElMessage } from 'element-plus'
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
