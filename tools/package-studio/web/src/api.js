import axios from 'axios'

const http = axios.create({ baseURL: '/api', timeout: 180000 })

export function errorMessage(error, fallback = '操作失败') {
  const data = error?.response?.data
  if (typeof data === 'string' && data.trim()) return data.trim()
  if (data?.detail) {
    if (Array.isArray(data.detail)) {
      return data.detail.map((item) => item.msg || JSON.stringify(item)).join('；')
    }
    return String(data.detail)
  }
  return error?.message || fallback
}

export const chooseDirectory = (initial = '', title = '') =>
  http.post('/dialog/directory', { initial, title })
export const chooseOpenFile = (initial = '', title = '') =>
  http.post('/dialog/open', { initial, title })
export const chooseSaveFile = (initial = '', defaultName = 'package.zip', title = '') =>
  http.post('/dialog/save', { initial, default_name: defaultName, title })
export const createWorkspace = (path) => http.post('/workspace/create', { path })
export const openWorkspace = (path) => http.post('/workspace/open', { path })
export const getWorkspace = (path) => http.get('/workspace', { params: { path } })
export const saveManifest = (path, manifest) =>
  http.put('/manifest', { path, manifest })
export const listPlugins = (path) => http.get('/plugins', { params: { path } })
export const getPluginTemplate = (kind) =>
  http.get('/plugin/template', { params: { kind } })
export const addPlugin = (payload) => http.post('/plugin', payload)
export const savePluginFile = (path, file, content) =>
  http.put('/plugin/file', { path, file, content })
export const deletePlugin = (path, file) =>
  http.delete('/plugin', { data: { path, file } })
export const readFile = (path, file) => http.get('/file', { params: { path, file } })
export const writeFile = (path, file, content) =>
  http.put('/file', { path, file, content })
export const listSheets = (path) => http.get('/sheets', { params: { path } })
export const saveSheet = (payload) => http.put('/sheet', payload)
export const validateWorkspace = (path) => http.post('/validate', { path })
export const buildPackage = (path) =>
  http.post('/build', { path }, { responseType: 'blob' })
export const importZipPath = (target, zipPath) =>
  http.post('/workspace/import-path', { target, zip_path: zipPath })
export const buildTo = (path, destination) =>
  http.post('/build-to', { path, destination })
export const importZip = (target, file) => {
  const form = new FormData()
  form.append('target', target)
  form.append('file', file)
  return http.post('/workspace/import', form, {
    headers: { 'Content-Type': 'multipart/form-data' },
  })
}
