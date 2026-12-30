import { spawnSync } from 'node:child_process'
import { resolve } from 'node:path'
import process from 'node:process'

// Django 负责创建与回收测试库、启动临时 ASGI 服务，并将随机端口传给 Playwright。
const python = resolve('..', '.venv', process.platform === 'win32' ? 'Scripts/python.exe' : 'bin/python')
const result = spawnSync(python, ['manage.py', 'test', 'apps.competition.tests_lifecycle'], {
  cwd: resolve('..', 'BusinessCompetitionManagerWeb'),
  // 测试 ASGI 服务使用临时请求线程，结束请求即释放连接，以便 Django 回收测试库。
  env: { ...process.env, GIPFEL_BROWSER_E2E: '1', PYTHONIOENCODING: 'utf-8', DATABASES_CONN_MAX_AGE: '0' },
  stdio: 'inherit',
})
if (result.error) throw result.error
process.exitCode = result.status ?? 1
