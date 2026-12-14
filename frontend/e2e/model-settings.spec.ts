import { expect, test, type Page } from '@playwright/test';
import type { Change } from '../src/modelSettingsApi';
import { baseMocks, openHome, project } from './fixtures/service';

const configPath = '/api/v1/models/config';
const instance = '0'.repeat(32);

async function openSettings(page: Page) {
  const settings = page.getByRole('button', { name: '本机设置' });
  const drawer = page.getByRole('button', { name: '打开会话栏' });
  if (await drawer.isVisible()) await drawer.click();
  await settings.press('ArrowDown');
  await page.getByRole('menuitem', { name: '模型配置' }).click();
  return { settings, dialog: page.getByRole('dialog', { name: '模型配置' }) };
}

test('first model can be tested before saving, then immediately appears in the model selector', async ({ page }, info) => {
  let saved = false, testId = '';
  const requests: { request_id: string; revision: string; change: Change; test_model_id?: string }[] = [];
  const service = await openHome(page, [
    { path: `/api/v1/scopes/${project}/models`, reply: route => route.fulfill({ json: saved
      ? { default_model_id: 'remote', model_ids: ['remote'] }
      : { error: { code: 'model_config_invalid' } }, status: saved ? 200 : 422 }) },
    { path: configPath, method: 'GET', reply: route => route.fulfill({ json: saved
      ? { state: 'ready', revision: 'next', default_model_id: 'remote',
        providers: [{ id: 'team', family: 'anthropic', base_url: 'https://gateway.example.invalid', has_key: true }],
        models: [{ id: 'remote', entry: { provider_id: 'team', model: 'remote' } }] }
      : { state: 'missing', revision: 'first', default_model_id: null, models: [], providers: [] } }) },
    { path: configPath + '/test', method: 'POST', reply: async route => {
      const body = route.request().postDataJSON();
      requests.push(body);
      testId = body.request_id;
      expect(route.request().headers()['x-service-instance']).toBe(instance);
      expect(route.request().headers()['x-request-id']).toBe(testId);
      await route.fulfill({ json: { request_id: testId, outcome: 'passed', reason: 'text_received', elapsed_ms: 30 } });
    } },
    { path: configPath + '/save', method: 'POST', reply: route => {
      const body = route.request().postDataJSON(); requests.push(body); saved = true;
      return route.fulfill({ json: { request_id: body.request_id, revision: 'next', applied: true } });
    } },
    ...baseMocks(),
  ]);
  const { settings, dialog } = await openSettings(page);
  await dialog.getByLabel('服务类型').selectOption('anthropic');
  await dialog.getByLabel('连接 ID').fill('team');
  await dialog.getByLabel('服务根地址').fill('https://gateway.example.invalid');
  await dialog.getByLabel('API Key').fill('fixture-key');
  await dialog.getByLabel('服务端模型名').fill('remote');
  await expect(dialog.getByLabel('本机模型 ID')).toHaveValue('remote');
  await dialog.getByRole('button', { name: '测试连接' }).click();
  await expect(dialog.getByText('测试成功')).toBeVisible();
  expect(saved).toBe(false);
  await dialog.getByRole('button', { name: '推理档位' }).click();
  await dialog.getByLabel('高（high）', { exact: true }).check();
  await expect(dialog.getByText('测试成功')).toHaveCount(0);
  await dialog.getByRole('button', { name: '保存并应用' }).click();
  await expect(dialog.getByText('配置已保存并生效。')).toBeVisible();
  await expect(dialog.getByRole('heading', { name: 'remote' })).toBeVisible();
  expect(requests).toHaveLength(2);
  expect(requests[0]).toMatchObject({ revision: 'first', test_model_id: 'remote', change: { model: { id: 'remote' } } });
  expect(requests[1].request_id).not.toBe(testId);
  expect(requests[1].test_model_id).toBeUndefined();
  expect(requests[1].change.model?.entry.thinking?.supported_levels).toEqual(['high']);
  expect((await page.evaluate(() => JSON.stringify(sessionStorage)))).not.toContain('fixture-key');
  await page.screenshot({ path: info.outputPath('model-settings.png') });
  await page.keyboard.press('Escape');
  await expect(dialog).toBeHidden();
  await expect(settings).toBeFocused();
  const backdrop = page.getByRole('button', { name: '关闭会话栏' });
  if (await backdrop.isVisible()) { await page.keyboard.press('Escape'); await expect(backdrop).toBeHidden(); }
  const model = page.getByRole('button', { name: /模型与推理强度：remote/ });
  await model.click();
  await expect(page.getByRole('radio', { name: 'remote' })).toBeChecked();
  await expect(page.getByRole('button', { name: '刷新模型配置' })).toHaveCount(0);
  service.expectNoUnexpectedRequests();
});

test('preserves a dirty edit on cancelled navigation and treats shared keys as write-only', async ({ page }) => {
  const snapshot = {
    state: 'ready', revision: 'initial', default_model_id: 'A',
    providers: [{ id: 'team', family: 'openai', base_url: 'https://gateway.example.invalid', has_key: true }],
    models: [{ id: 'A', entry: { provider_id: 'team', model: 'alpha', api: 'chat_completions', request: { tool_stream: false } } },
      { id: 'B', entry: { provider_id: 'team', model: 'beta', api: 'responses' } }],
  };
  const service = await openHome(page, [
    { path: configPath, reply: route => route.fulfill({ json: snapshot }) },
    ...baseMocks(),
  ]);
  const { dialog } = await openSettings(page);
  if (!(await dialog.getByLabel('服务端模型名').isVisible())) await dialog.getByRole('button', { name: 'A 默认' }).click();
  await dialog.getByLabel('服务端模型名').fill('unsaved edit');
  page.once('dialog', prompt => prompt.dismiss());
  await dialog.getByRole('button', { name: '编辑连接', exact: true }).click();
  await expect(dialog.getByLabel('服务端模型名')).toHaveValue('unsaved edit');
  page.once('dialog', prompt => prompt.accept());
  await dialog.getByRole('button', { name: '编辑连接', exact: true }).click();
  await expect(dialog.getByText(/保存时使用原密钥/)).toBeVisible();
  await expect(dialog.getByLabel('API Key')).toHaveCount(0);
  await expect(dialog.getByLabel('测试目标')).toHaveValue('A');
  await dialog.getByLabel('服务根地址').fill('https://new.example.invalid');
  await expect(dialog.getByLabel('API Key')).toHaveValue('');
  await expect(dialog.getByText('受影响的模型：A、B')).toBeVisible();
  await dialog.getByLabel('API Key').fill('fixture-secret');
  await dialog.getByLabel('服务根地址').fill('https://another.example.invalid');
  await expect(dialog.getByLabel('API Key')).toHaveValue('');
  await expect(dialog.getByRole('button', { name: '保存并应用' })).toBeDisabled();
  expect(service.commandPosts()).toEqual([]);
  service.expectNoUnexpectedRequests();
});

test('holds a new conversation draft until the saved model directory can be read', async ({ page }) => {
  const modelPath = `/api/v1/scopes/${project}/models`;
  const snapshot = {
    state: 'ready', revision: 'initial', default_model_id: 'A',
    providers: [{ id: 'team', family: 'anthropic', base_url: null, has_key: true }],
    models: ['A', 'B'].map(id => ({ id, entry: { provider_id: 'team', model: 'remote-' + id } })),
  };
  let saved = false, failRead = true;
  const service = await openHome(page, [
    { path: configPath, reply: route => route.fulfill({ json: snapshot }) },
    { path: configPath + '/save', method: 'POST', reply: route => {
      const body = route.request().postDataJSON();
      expect(body.change).toMatchObject({ make_default: true, model: { id: 'B' } });
      saved = true;
      snapshot.default_model_id = 'B'; snapshot.revision = 'updated';
      return route.fulfill({ json: { request_id: body.request_id, revision: 'updated', applied: true } });
    } },
    { path: modelPath, reply: route => saved && failRead ? route.abort('failed')
      : route.fulfill({ json: { default_model_id: snapshot.default_model_id, model_ids: ['A', 'B'] } }) },
    ...baseMocks(),
  ]);
  await expect(page.getByRole('button', { name: /模型与推理强度：A/ })).toBeEnabled();
  const composer = page.locator('textarea:visible').first();
  await composer.fill('保留要发送的消息');
  const { dialog, settings } = await openSettings(page);
  await dialog.getByRole('button', { name: 'B', exact: true }).click();
  await dialog.getByLabel('新会话默认').check();
  await dialog.getByRole('button', { name: '保存并应用' }).click();
  await expect(dialog.getByText('配置已保存并生效。')).toBeVisible();
  await expect(dialog.getByRole('heading', { name: 'B' })).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(dialog).toBeHidden();
  await expect(settings).toBeFocused();
  const backdrop = page.getByRole('button', { name: '关闭会话栏' });
  if (await backdrop.isVisible()) { await page.keyboard.press('Escape'); await expect(backdrop).toBeHidden(); }
  const send = page.getByRole('button', { name: '发送消息' });
  await expect(send).toBeDisabled();
  await expect(composer).toHaveValue('保留要发送的消息');
  failRead = false;
  await page.getByRole('button', { name: '重新读取模型列表' }).click();
  await expect(page.getByRole('button', { name: /模型与推理强度：B/ })).toBeEnabled();
  await expect(send).toBeEnabled();
  await expect(composer).toHaveValue('保留要发送的消息');
  expect(service.commandPosts()).toEqual(['POST ' + configPath + '/save']);
  service.expectNoUnexpectedRequests();
});

test('opens a projected legacy catalog without issuing writes', async ({ page }) => {
  const providers = [
    { id: 'native', family: 'openai', base_url: null, has_key: true },
    { id: 'gateway', family: 'openai', base_url: 'https://gateway.example.invalid/v1', has_key: true },
    { id: 'messages', family: 'anthropic', base_url: null, has_key: true },
    { id: 'local', family: 'ollama', base_url: 'http://127.0.0.1:11434', has_key: false },
  ];
  const snapshot = {
    state: 'ready', revision: 'legacy', default_model_id: 'A', providers,
    models: [
      { id: 'A', entry: { provider_id: 'native', model: 'remote-A', api: 'responses' } },
      { id: '共享', entry: { provider_id: 'gateway', model: 'remote-B', api: 'chat_completions' } },
      { id: '消息', entry: { provider_id: 'messages', model: 'remote-C' } },
      { id: '离线', entry: { provider_id: 'local', model: 'remote-D' } },
    ],
  };
  const service = await openHome(page, [
    { path: configPath, method: 'GET', reply: route => route.fulfill({ json: snapshot }) },
    ...baseMocks(),
  ]);
  const { dialog } = await openSettings(page);
  const list = dialog.getByRole('complementary', { name: '已配置模型' });
  await expect(list.getByText('OpenAI', { exact: true })).toHaveCount(2);
  await expect(list.getByText('Anthropic', { exact: true })).toBeVisible();
  await expect(list.getByText('Ollama', { exact: true })).toBeVisible();
  await list.getByRole('button', { name: '共享', exact: true }).click();
  await expect(dialog.getByLabel('接口协议')).toHaveValue('chat_completions');
  await expect(dialog.getByLabel('API Key')).toHaveCount(0);
  await page.keyboard.press('Escape');
  await expect(dialog).toBeHidden();
  expect(service.commandPosts()).toEqual([]);
  service.expectNoUnexpectedRequests();
});
